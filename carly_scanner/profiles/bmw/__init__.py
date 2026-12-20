"""BMW D-CAN profile (E-series 03/2007+, F-series). Everything BMW-specific here
is UNVERIFIED until confirmed against the real car — see ``modules.py``."""

from carly_scanner.profiles.bmw.chassis import ChassisInfo, assess
from carly_scanner.profiles.bmw.dcan import BmwDcan, ModuleDtcs, ModuleProbe
from carly_scanner.profiles.bmw.modules import (
    CANDIDATES,
    E_SERIES,
    F_SERIES,
    G_SERIES,
    TABLES,
    UNVERIFIED,
    ChassisTable,
    module_name,
)

__all__ = [
    "CANDIDATES",
    "E_SERIES",
    "F_SERIES",
    "G_SERIES",
    "TABLES",
    "UNVERIFIED",
    "BmwDcan",
    "ChassisInfo",
    "ChassisTable",
    "ModuleDtcs",
    "ModuleProbe",
    "assess",
    "module_name",
]
