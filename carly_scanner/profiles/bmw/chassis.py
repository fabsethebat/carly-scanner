"""Chassis-generation selection (``--chassis auto|e|f|g``).

The only thing read from the VIN is the model-year character (position 10).
It is used to tell the user what to expect. It is *not* used to guess the
chassis beyond that: in ``auto`` mode the E-series table is used unless the
model year clearly predates the F-series, and the console says so.

Position 10 is mandatory as model year only in North America; most
manufacturers (BMW included) also fill it elsewhere, but it stays a hint.
Model-year codes repeat every 30 years, so a code can stand for two years
(e.g. ``T`` = 1996 or 2026).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field

from carly_scanner.profiles.bmw.modules import E_SERIES, TABLES, ChassisTable

CHASSIS_CHOICES = ("auto", "e", "f", "g")

# Model-year codes for 1980..2009; the cycle repeats every 30 years (A = 2010).
_YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"
OBD2_FIRST_YEAR = 1996  # no OBD-II mode 09 VIN before this
DCAN_FIRST_YEAR = 2007  # D-CAN on the OBD socket from 03/2007 production
F_SERIES_FIRST_YEAR = 2009  # first F-series (F01) is model year 2009
G_SERIES_FIRST_YEAR = 2016  # first G-series (G11/G12) is model year 2016

PRE_2007_WARNING = (
    "Model year before 2007: on E-series built before 03/2007 the modules are on "
    "K-line (DS2/KWP), which a stock ELM327/Carly adapter cannot reach. Only engine "
    "OBD-II (emissions) will work; the BMW module scan will most likely find nothing. "
    "K-line is not attempted."
)
G_SERIES_WARNING = (
    "G-series: module diagnostics are mainly over DoIP (Ethernet), so module access "
    "through this adapter is expected to be limited or absent. Generic OBD-II still "
    "runs. There is no G-series module table (no labels, no quick-scan list)."
)


@dataclass
class Note:
    level: str  # "info" or "warning"
    text: str


@dataclass
class ChassisInfo:
    choice: str  # what the user asked for: auto/e/f/g
    table: ChassisTable
    vin: str | None
    year_code: str | None = None
    model_years: list[int] = field(default_factory=list)
    clear: bool = False  # auto: did the model year settle which table to use?
    pre_2007: bool = False
    g_series: bool = False  # chosen, or possible from the model year
    notes: list[Note] = field(default_factory=list)

    @property
    def warnings(self) -> list[str]:
        return [n.text for n in self.notes if n.level == "warning"]

    @property
    def model_year_text(self) -> str:
        if not self.model_years:
            return "unknown"
        return " or ".join(str(y) for y in self.model_years)

    def banner_warnings(self) -> list[str]:
        """Short one-line forms of the warnings, for the TUI banner (the full
        texts go to the raw console and the session log)."""
        out = []
        years = self.model_years
        single = years[0] if len(years) == 1 else None
        if self.pre_2007:
            out.append("Pre-03/2007 E-series: modules are on K-line → engine OBD-II only")
        if self.g_series:
            out.append(
                "G-series: module access limited (DoIP) — generic OBD-II still runs"
                if self.choice == "g"
                else "If this is a G-series: module access limited (DoIP)"
            )
        if self.choice == "auto" and not self.clear:
            out.append("Chassis unclear from VIN → E-series labels (--chassis f for F-series)")
        if self.choice == "f" and single is not None and single < F_SERIES_FIRST_YEAR:
            out.append(f"Model year {single} predates the F-series — check --chassis")
        return out

    def summary(self) -> str:
        how = "chosen" if self.choice != "auto" else ("auto" if self.clear else "auto, fallback")
        return f"{self.table.title} table ({how}); model year {self.model_year_text}"


def vin_model_years(
    vin: str | None, *, this_year: int | None = None
) -> tuple[str | None, list[int]]:
    """Return ``(code, candidate years)`` from VIN position 10.

    Candidates are limited to OBD-II era years up to next year's models.
    An invalid VIN or code gives an empty list.
    """
    if not vin:
        return None, []
    v = vin.strip().upper()
    if len(v) != 17:
        return None, []
    code = v[9]
    i = _YEAR_CODES.find(code)
    if i < 0:
        return code, []
    latest = (this_year or datetime.date.today().year) + 1
    years = [1980 + i + 30 * k for k in range(3)]
    return code, [y for y in years if OBD2_FIRST_YEAR <= y <= latest]


def assess(choice: str, vin: str | None, *, this_year: int | None = None) -> ChassisInfo:
    """Pick the module table and collect what to tell the user."""
    choice = choice.lower()
    if choice not in CHASSIS_CHOICES:
        raise ValueError(f"chassis must be one of {CHASSIS_CHOICES}, got {choice!r}")
    code, years = vin_model_years(vin, this_year=this_year)
    table = E_SERIES if choice == "auto" else TABLES[choice]
    info = ChassisInfo(choice, table, vin, code, years)
    add = info.notes.append

    if not years:
        why = (
            "VIN not available (mode 09)"
            if not vin
            else f"VIN position 10 {code!r} is not a model-year code"
            if code
            else "VIN is not 17 characters"
        )
        add(Note("info", f"Model year unknown: {why}."))
    else:
        add(Note("info", f"VIN position 10 {code!r} → model year {info.model_year_text}."))

    single = years[0] if len(years) == 1 else None
    if single is not None and single < DCAN_FIRST_YEAR:
        info.pre_2007 = True
        add(Note("warning", PRE_2007_WARNING))
    elif single == DCAN_FIRST_YEAR:
        add(
            Note(
                "info",
                "Model year 2007: D-CAN is only on cars built from 03/2007. If no "
                "modules answer, the car was probably built before that (engine "
                "OBD-II only).",
            )
        )
    elif len(years) > 1:
        add(Note("info", "The model-year code is ambiguous (30-year cycle)."))
        if any(y < DCAN_FIRST_YEAR for y in years):
            add(Note("info", f"If it is {min(years)}: {PRE_2007_WARNING}"))

    if choice == "auto":
        if single is not None and single < F_SERIES_FIRST_YEAR:
            info.clear = True
            add(Note("info", "Model year predates the F-series → E-series table."))
        else:
            if single is not None and single >= G_SERIES_FIRST_YEAR:
                info.g_series = True
                add(
                    Note(
                        "warning",
                        f"Model year {single}: F- or G-series. If this is a G-series: "
                        + G_SERIES_WARNING,
                    )
                )
            elif single is not None:
                add(Note("info", f"Model year {single}: E- or F-series both possible."))
            add(
                Note(
                    "warning",
                    "Chassis not clear from the VIN — falling back to the E-series "
                    "table (labels + quick-scan list only). Use --chassis f if this is "
                    "an F-series; the full scan 0x00-0x7F finds modules either way.",
                )
            )
    else:
        add(Note("info", f"Chassis chosen: {table.title}."))
        if choice == "g":
            info.g_series = True
            add(Note("warning", G_SERIES_WARNING))
        elif choice == "f" and single is not None and single < F_SERIES_FIRST_YEAR:
            add(
                Note(
                    "warning",
                    f"Model year {single} predates the F-series — check --chassis.",
                )
            )
    return info
