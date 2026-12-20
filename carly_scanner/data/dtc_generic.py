"""Plain-text meanings for *generic* (SAE J2012 / ISO 15031-6) diagnostic codes.

Curated deliberately small: only well-established generic codes whose
standard wording is widely documented are included. Anything not listed is
shown as the code + "unknown" — no meaning is ever guessed. Manufacturer
specific ranges (P1xxx, P3xxx, B1/C1/U1…) are never looked up here.
"""

from __future__ import annotations

_FIXED: dict[str, str] = {
    "P0010": 'Camshaft Position Actuator Circuit "A" (Bank 1)',
    "P0011": 'Camshaft Position "A" - Timing Over-Advanced or System Performance (Bank 1)',
    "P0012": 'Camshaft Position "A" - Timing Over-Retarded (Bank 1)',
    "P0013": 'Camshaft Position Actuator Circuit "B" (Bank 1)',
    "P0014": 'Camshaft Position "B" - Timing Over-Advanced or System Performance (Bank 1)',
    "P0015": 'Camshaft Position "B" - Timing Over-Retarded (Bank 1)',
    "P0016": "Crankshaft Position - Camshaft Position Correlation (Bank 1 Sensor A)",
    "P0017": "Crankshaft Position - Camshaft Position Correlation (Bank 1 Sensor B)",
    "P0030": "HO2S Heater Control Circuit (Bank 1 Sensor 1)",
    "P0031": "HO2S Heater Control Circuit Low (Bank 1 Sensor 1)",
    "P0032": "HO2S Heater Control Circuit High (Bank 1 Sensor 1)",
    "P0036": "HO2S Heater Control Circuit (Bank 1 Sensor 2)",
    "P0037": "HO2S Heater Control Circuit Low (Bank 1 Sensor 2)",
    "P0038": "HO2S Heater Control Circuit High (Bank 1 Sensor 2)",
    "P0100": "Mass or Volume Air Flow Circuit",
    "P0101": "Mass or Volume Air Flow Circuit Range/Performance",
    "P0102": "Mass or Volume Air Flow Circuit Low Input",
    "P0103": "Mass or Volume Air Flow Circuit High Input",
    "P0105": "Manifold Absolute Pressure/Barometric Pressure Circuit",
    "P0106": "Manifold Absolute Pressure/Barometric Pressure Circuit Range/Performance",
    "P0107": "Manifold Absolute Pressure/Barometric Pressure Circuit Low Input",
    "P0108": "Manifold Absolute Pressure/Barometric Pressure Circuit High Input",
    "P0110": "Intake Air Temperature Circuit",
    "P0111": "Intake Air Temperature Circuit Range/Performance",
    "P0112": "Intake Air Temperature Circuit Low Input",
    "P0113": "Intake Air Temperature Circuit High Input",
    "P0115": "Engine Coolant Temperature Circuit",
    "P0116": "Engine Coolant Temperature Circuit Range/Performance",
    "P0117": "Engine Coolant Temperature Circuit Low Input",
    "P0118": "Engine Coolant Temperature Circuit High Input",
    "P0120": 'Throttle/Pedal Position Sensor/Switch "A" Circuit',
    "P0121": 'Throttle/Pedal Position Sensor/Switch "A" Circuit Range/Performance',
    "P0122": 'Throttle/Pedal Position Sensor/Switch "A" Circuit Low Input',
    "P0123": 'Throttle/Pedal Position Sensor/Switch "A" Circuit High Input',
    "P0125": "Insufficient Coolant Temperature for Closed Loop Fuel Control",
    "P0128": "Coolant Thermostat (Coolant Temperature Below Thermostat Regulating Temperature)",
    "P0170": "Fuel Trim (Bank 1)",
    "P0171": "System Too Lean (Bank 1)",
    "P0172": "System Too Rich (Bank 1)",
    "P0173": "Fuel Trim (Bank 2)",
    "P0174": "System Too Lean (Bank 2)",
    "P0175": "System Too Rich (Bank 2)",
    "P0200": "Injector Circuit/Open",
    "P0220": 'Throttle/Pedal Position Sensor/Switch "B" Circuit',
    "P0230": "Fuel Pump Primary Circuit",
    "P0300": "Random/Multiple Cylinder Misfire Detected",
    "P0325": "Knock Sensor 1 Circuit (Bank 1 or Single Sensor)",
    "P0335": 'Crankshaft Position Sensor "A" Circuit',
    "P0336": 'Crankshaft Position Sensor "A" Circuit Range/Performance',
    "P0340": 'Camshaft Position Sensor "A" Circuit (Bank 1 or Single Sensor)',
    "P0341": 'Camshaft Position Sensor "A" Circuit Range/Performance (Bank 1 or Single Sensor)',
    "P0400": "Exhaust Gas Recirculation Flow",
    "P0401": "Exhaust Gas Recirculation Flow Insufficient Detected",
    "P0402": "Exhaust Gas Recirculation Flow Excessive Detected",
    "P0410": "Secondary Air Injection System",
    "P0411": "Secondary Air Injection System Incorrect Flow Detected",
    "P0420": "Catalyst System Efficiency Below Threshold (Bank 1)",
    "P0430": "Catalyst System Efficiency Below Threshold (Bank 2)",
    "P0440": "Evaporative Emission System",
    "P0441": "Evaporative Emission System Incorrect Purge Flow",
    "P0442": "Evaporative Emission System Leak Detected (small leak)",
    "P0446": "Evaporative Emission System Vent Control Circuit",
    "P0455": "Evaporative Emission System Leak Detected (large leak)",
    "P0456": "Evaporative Emission System Leak Detected (very small leak)",
    "P0500": 'Vehicle Speed Sensor "A"',
    "P0505": "Idle Air Control System",
    "P0506": "Idle Air Control System RPM Lower Than Expected",
    "P0507": "Idle Air Control System RPM Higher Than Expected",
    "P0560": "System Voltage",
    "P0562": "System Voltage Low",
    "P0563": "System Voltage High",
    "P0600": "Serial Communication Link",
    "P0601": "Internal Control Module Memory Checksum Error",
    "P0602": "Control Module Programming Error",
    "P0603": "Internal Control Module Keep Alive Memory (KAM) Error",
    "P0604": "Internal Control Module Random Access Memory (RAM) Error",
    "P0605": "Internal Control Module Read Only Memory (ROM) Error",
    "P0700": "Transmission Control System (MIL Request)",
    "P0715": 'Input/Turbine Speed Sensor "A" Circuit',
    "P0720": "Output Speed Sensor Circuit",
    "P0730": "Incorrect Gear Ratio",
    "U0001": "High Speed CAN Communication Bus",
    "U0100": 'Lost Communication With ECM/PCM "A"',
    "U0101": "Lost Communication With TCM",
}

# O2 sensor families: P0130-P0141 (bank 1), P0150-P0161 (bank 2)
_O2_SUFFIX = [
    "Circuit",
    "Circuit Low Voltage",
    "Circuit High Voltage",
    "Circuit Slow Response",
    "Circuit No Activity Detected",
    "Heater Circuit",
]


def _build() -> dict[str, str]:
    d = dict(_FIXED)
    for bank, base in ((1, 130), (2, 150)):  # decimal digits, not hex arithmetic
        for sensor in (1, 2):
            for i, suffix in enumerate(_O2_SUFFIX):
                code = base + (sensor - 1) * 6 + i
                d[f"P0{code}"] = f"O2 Sensor {suffix} (Bank {bank} Sensor {sensor})"
    for cyl in range(1, 13):
        d[f"P03{cyl:02d}"] = f"Cylinder {cyl} Misfire Detected"
    for cyl in range(1, 9):
        d[f"P020{cyl}"] = f"Injector Circuit/Open - Cylinder {cyl}"
    for i, letter in enumerate("ABCDEFGH"):
        d[f"P035{i + 1}"] = f'Ignition Coil "{letter}" Primary/Secondary Circuit'
    return d


GENERIC_DTCS = _build()

SYSTEMS = {"P": "Powertrain", "C": "Chassis", "B": "Body", "U": "Network"}


def is_generic(code: str) -> bool:
    """True for SAE-controlled ranges (P0, P2, P34-P39, C0, B0, U0, U3)."""
    if len(code) != 5:
        return False
    sys_, d1 = code[0], code[1]
    if sys_ == "P":
        return d1 in "02" or (d1 == "3" and code[2] in "456789")
    return d1 in "03" if sys_ == "U" else d1 == "0"


def describe(code: str) -> tuple[str, bool]:
    """Return ``(text, known)``. Unknown codes return 'unknown' — never a guess."""
    code = code.upper()
    if code in GENERIC_DTCS:
        return GENERIC_DTCS[code], True
    system = SYSTEMS.get(code[:1], "?")
    if is_generic(code):
        return f"unknown (generic {system} code, not in built-in dictionary)", False
    return f"unknown (manufacturer-specific {system} code)", False
