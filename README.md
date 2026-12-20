# Carly Scanner

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
[![CI](https://github.com/fabsethebat/carly-scanner/actions/workflows/ci.yml/badge.svg)](https://github.com/fabsethebat/carly-scanner/actions/workflows/ci.yml)
![Mode](https://img.shields.io/badge/mode-read--only-orange)

A **read-only** OBD-II + BMW D-CAN diagnostic tool with a terminal UI, for
ELM327-compatible adapters — primarily the **Carly Universal** over Bluetooth LE, but also
serial (USB / rfcomm) and WiFi ELM327 clones.

Everything can be run without a car: a built-in simulated adapter (mock ELM327 v1.4 +
simulated BMW E87) is the default, and the whole test suite runs against it.

> **Not affiliated with Carly or BMW.** "Carly" refers only to the third-party
> adapter hardware this tool can talk to. No proprietary BMW data files or GPL code are included.

![BMW tab: module summary and fault memory (mock, 140×45)](docs/screenshots/after/140x45-4-bmw.svg)

<details>
<summary>More screenshots (live data, small terminals)</summary>

| Live data (140×45) | BMW tab at 80×24 |
|---|---|
| ![Live tab](docs/screenshots/after/140x45-1-live.svg) | ![BMW tab, 80x24](docs/screenshots/after/80x24-4-bmw.svg) |
| **Trouble codes (100×30)** | **Live data at 100×30** |
| ![Trouble codes](docs/screenshots/after/100x30-2-dtc.svg) | ![Live tab, 100x30](docs/screenshots/after/100x30-1-live.svg) |

All screenshots are taken against the built-in mock (`python docs/screenshots/capture.py`);
before/after sets for the layout work are in [`docs/screenshots/`](docs/screenshots/).
</details>

---

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Tested on](#tested-on)
- [Installation](#installation)
- [Supported BMWs](#supported-bmws)
- [Quick start](#quick-start)
- [First real test (checklist)](#first-real-test-checklist)
- [Command-line reference](#command-line-reference)
- [Terminal UI](#terminal-ui)
- [BMW D-CAN (phase 2) — UNVERIFIED](#bmw-d-can-phase-2--unverified)
- [Safety model (read-only)](#safety-model-read-only)
- [Performance](#performance)
- [Session logs](#session-logs)
- [Troubleshooting](#troubleshooting)
- [Architecture](#architecture)
- [Development](#development)
- [Project status & roadmap](#project-status--roadmap)
- [Disclaimer](#disclaimer)
- [License](#license)

---

## Features

**Generic OBD-II (any car, 2001+ petrol / 2004+ diesel in the EU)**
- Live data: ~100 mode 01 PIDs with SAE J1979 formulas and units, gauges for the key values
- Trouble codes: stored (03), pending (07) and permanent (0A), with a built-in dictionary
  of 136 well-established generic SAE J2012 codes — unknown codes are shown as "unknown",
  never guessed
- Readiness monitors (spark + diesel), freeze frame (mode 02), vehicle info (VIN, CALID, ECU names)
- Clear trouble codes (mode 04) — guarded, always confirmed, see [Safety](#safety-model-read-only)

**BMW D-CAN (experimental) — E-series 03/2007+, F-series**
- Per-generation module tables (`--chassis auto|e|f`), model year read from the VIN
- Module discovery (quick scan of the table's candidates or full scan 0x00–0x7F)
- Per-module fault memory via UDS 0x19, with KWP2000 0x18 fallback
- Everything BMW-specific is clearly marked **UNVERIFIED**

**Adapters / transports**
- Carly Universal over **Bluetooth LE** (service 0xFFE0 / characteristic 0xFFE1, no pairing)
- Serial ELM327 (`/dev/rfcomm0`, `/dev/ttyUSB0`, …)
- WiFi ELM327 over TCP
- Built-in **mock** adapter + simulated car

**Tooling**
- Textual TUI with an always-visible raw console showing every byte sent and received
- Headless `dump` report for quick tests in the car
- JSONL session logs with a built-in log browser
- Speed benchmark (`bench`)

## Requirements

- Python **3.11+**
- Linux with BlueZ for BLE (`bluetoothctl`); serial/TCP/mock work anywhere Python does
- Optional: `pyserial` for serial adapters (installed by the `serial` extra)

## Tested on

| Platform | Status |
|---|---|
| **Linux + BlueZ** | Target platform — BLE, serial, TCP and mock |
| Windows | Untested with an adapter (the mock-based test suite passes) |
| macOS | Untested |

CI runs the test suite, ruff and mypy on Python 3.11, 3.12 and 3.13 (ubuntu-latest). What has
been verified against a real car is listed per release in [`CHANGELOG.md`](CHANGELOG.md).

## Installation

```bash
git clone https://github.com/fabsethebat/carly-scanner.git
cd carly-scanner

# with uv
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev,serial]"

# or with plain pip
python -m venv .venv && .venv/bin/pip install -e ".[dev,serial]"
```

This also installs a `carly-scanner` console script.

## Supported BMWs

The scope is BMW only. What works depends on the chassis generation and on when the car was
built, because the OBD socket wiring changed over time.

| Car | Status | What you get |
|---|---|---|
| **E-series, built 03/2007 or later** (E8x/E9x/E6x/E7x …) | **Target** | Engine OBD-II + BMW module scan and fault memory over D-CAN |
| **F-series** | Expected to work, **unverified** | Engine OBD-II + module scan (UDS) — use `--chassis f` for F-series labels |
| **E-series, built before 03/2007** | Engine OBD-II only | Modules are on K-line (DS2/KWP), which a stock ELM327/Carly adapter can't reach. K-line is not attempted; a warning is shown in the TUI and in `dump` |
| **G-series** | Limited | Generic OBD-II runs. Module diagnostics are mainly over DoIP (Ethernet) → module access is expected to be limited or absent. No G-series implementation |

`--chassis auto` (the default) only reads the model-year character (VIN position 10) to tell
you what to expect. It does not guess the chassis beyond that: if the model year doesn't make
the generation clear (anything from model year 2009 on, or an unreadable VIN), the E-series
table is used and the console says so. The tables only change module **labels** and the
**quick-scan list** — the full scan (0x00–0x7F) finds modules regardless.

## Quick start

```bash
# MOCK (default, safe): simulated ELM327 v1.4 + simulated E87
.venv/bin/python -m carly_scanner

# REAL Carly adapter over BLE (auto-scans for 0xFFE0 / "Carly" name)
.venv/bin/python -m carly_scanner --ble
.venv/bin/python -m carly_scanner --ble AA:BB:CC:DD:EE:FF    # fixed address
.venv/bin/python -m carly_scanner scan-ble                   # list nearby adapters

# Other ELM327 adapters
.venv/bin/python -m carly_scanner --serial /dev/rfcomm0
.venv/bin/python -m carly_scanner --tcp 192.168.0.10:35000

# Headless report (no TUI) — good for the first test in the car
.venv/bin/python -m carly_scanner dump --ble
.venv/bin/python -m carly_scanner dump --ble --bmw          # + BMW module scan

# Speed benchmark (mock only)
.venv/bin/python -m carly_scanner bench
```

## First real test (checklist)

Run these in order. Nothing here writes to the car; stop at the first step that fails and
keep its output.

- [ ] Ignition ON, adapter in the OBD socket, Carly app closed on the phone (see below)
- [ ] `.venv/bin/python -m carly_scanner scan-ble` — the adapter shows up (note its address)
- [ ] `.venv/bin/python -m carly_scanner dump --ble` — VIN, live PIDs and DTCs come back;
      check the **Chassis** lines (model year, warnings)
- [ ] `.venv/bin/python -m carly_scanner dump --ble --bmw` — the BMW module list and summary
      (add `--chassis f` on an F-series)
- [ ] Save the session log: the path is printed at the end of `dump`
      (`~/.local/share/carly_scanner/sessions/*.jsonl`); copy it together with the terminal
      output before running anything else

### Before the first test in the car

1. Ignition ON (engine may be running). Adapter in the OBD socket, LED lit.
2. Bluetooth on on the PC (`bluetoothctl power on`). BLE requires **no pairing**.
3. Close the Carly app on your phone — the adapter only accepts one connection at a time.
4. Run `scan-ble`, then `dump --ble`, then the TUI.

## Command-line reference

```
python -m carly_scanner [tui|dump|scan-ble|bench] [transport] [options]
```

| Command | What it does |
|---|---|
| `tui` (default) | Start the terminal UI |
| `dump` | Print a headless report: adapter info, VIN, live PIDs, DTCs, readiness, freeze frames |
| `scan-ble` | Scan 6 s for BLE adapters and list address, name and RSSI |
| `bench` | Run the live-data speed benchmark against the mock |

| Transport (pick one) | Meaning |
|---|---|
| `--mock` | Simulated adapter + car (default) |
| `--ble [ADDRESS]` | Carly BLE adapter; omit the address to auto-scan |
| `--serial PORT` | Serial ELM327 (`--baud`, default 38400) |
| `--tcp HOST[:PORT]` | WiFi ELM327 (default port 35000) |

| Option | Meaning |
|---|---|
| `--protocol 6` | ELM protocol (default 6 = ISO 15765-4 CAN 11-bit 500k, like the E87). `auto` = ATSP0 |
| `--allow-clear-dtc` | Allow OBD mode 04 (clear trouble codes) against a **real** car. Without it, 04 is always blocked against real hardware. A confirmation dialog is always shown. |
| `--log-dir DIR` | Where session logs are saved (default `~/.local/share/carly_scanner/sessions`) |
| `--no-log` | Don't save session logs |
| `--bmw` | `dump` only: also scan BMW D-CAN modules |
| `--full-scan` | `dump --bmw` only: probe every address 0x00–0x7F instead of the quick-scan list |
| `--chassis auto\|e\|f\|g` | BMW module table (labels + quick-scan list). `auto` (default) reads the model year from the VIN; if it doesn't settle the chassis, the E-series table is used and the console says so. `g` only shows the G-series warning (no table) |
| `--mock-car e\|e-pre2007\|f` | Mock: simulated car (default `f` with `--chassis f`, else `e`) |
| `--mock-latency S` | Mock: simulated round trip per request (default 0.03) |
| `--mock-tail S` | Mock: simulated ELM wait for extra ECUs (default 0.05) |

## Terminal UI

| Key | Function |
|---|---|
| `1`–`5` | Tabs: Live · Trouble codes · Vehicle · BMW · Logs |
| `r` | Read trouble codes (stored/pending/permanent), readiness and freeze frame |
| `c` | Clear trouble codes (confirmation; blocked against a real car without `--allow-clear-dtc`) |
| `p` | Pause/start live data |
| `s` / `S` / `m` | BMW quick scan / full scan / read fault memory |
| `F2` | Raw console: normal → large → hidden (fully off) → normal |
| `F3` | Show/hide live polling in the raw console |
| `ctrl+l` / `ctrl+r` | Clear console / reconnect |
| `q` | Quit |

The status bar is color-coded (**MOCK** vs **REAL ADAPTER**) and shows ELM version, protocol,
battery voltage, VIN, live polling rate and command latency. The raw console at the bottom
shows **every** command sent (→) and response (←) with latency; blocked commands are shown
with a red ✖.

## BMW D-CAN (phase 2) — UNVERIFIED

The **4 BMW** tab (or `dump --bmw`) addresses the D-CAN modules (E-series 03/2007+, F-series):
tester 0x6F1, module address as ISO-TP extended address (`ATCEA`), responses on 0x600+address.
See [Supported BMWs](#supported-bmws) for which cars this applies to.

- `s` quick scan (the chassis table's candidates) · `S` full scan 0x00–0x7F · `m` read fault memory
- After `m`, the module table shows one summary line per module: address, label, dialect
  (UDS 0x19 / KWP 0x18), number of DTCs, error if any. `dump --bmw` prints the same summary.
- Trouble codes are read with UDS 0x19 02, with fallback to KWP2000 0x18 (older E-series modules).
- **Everything BMW-specific is marked UNVERIFIED**: module names, addresses, KWP status bits.
  BMW trouble codes are shown only as hex + raw bytes — the program has no BMW fault texts.
- D-CAN is on the OBD socket from **03/2007**. If no modules answer on an older E87, that
  is most likely the reason (generic OBD still works).
- Service/CBS reset, coding, coding backup and adaptation reset exist only as stubs and are
  **not implemented** (they require writes).

### Your own fault code texts (optional)

The program ships no BMW fault texts. If you have confirmed texts for your car (e.g. from ISTA
or the Carly app), put them in `~/.config/carly_scanner/bmw_dtc_texts.json`
(`$XDG_CONFIG_HOME` is respected). Texts can be global or per module address; a
module-specific text wins. Codes without a text are still shown as hex + raw bytes. An empty
template ships as `carly_scanner/data/bmw_dtc_texts.json`.

```json
{
  "global":  { "2A8F": "text for this code in any module" },
  "modules": {
    "12": { "2ED8": "text for code 2ED8 in module 0x12 only" },
    "60": { "930000": "text for code 930000 in module 0x60 only" }
  }
}
```

The texts above are placeholders — only add texts you have confirmed yourself. A broken file is
ignored with a warning in the raw console.

Confirm a module name by comparing with a known-good tool, then move it from the table's
`candidates` to its `verified` dict in `carly_scanner/profiles/bmw/modules.py` (one table
per generation: `E_SERIES`, `F_SERIES`).

## Safety model (read-only)

Everything sent to the adapter goes through `core/safety.py`, which is a **whitelist**:

- Read services only: OBD 01/02/03/06/07/09/0A, UDS 0x10 (default/extended
  session only), 0x19, 0x22, 0x3E; KWP2000 0x17/0x18/0x1A/0x21.
- Everything else is rejected — including UDS 0x2E/0x27/0x31/0x11/0x14/0x28/0x2F/0x3B/0x34-37/0x85,
  OBD 08, and adapter firmware commands (AT@BL, ATBLUS, AT HEALTH, ATPP, ATBRD, ATCAF0, ST/VT extensions).
- Control characters and multiple commands in one string are rejected (no CR/LF injection).
- Addressing-aware check in `Session.command()`: with an 11-bit header in the 0x6xx range (BMW
  tester 0x6F1) and no `ATCEA`, the ELM puts the ISO-TP PCI byte first and a module would read
  `payload[1]` as the service (e.g. `02 11 01` looks like OBD mode 02 but would arrive as
  ECUReset). Such payloads are blocked; so are payloads after an unanswered `ATSH` (header
  unknown). The adapter-state cache follows every AT command, and `ATZ`/`ATWS`/`ATD` reset it.
- OBD 04 (clear) only against the mock, or against a real car with `--allow-clear-dtc` + confirmation.
  A snapshot of the codes is written to the session log before clearing.
- After a timeout, an empty CR is **never** sent (the ELM327 would repeat the previous command).

## Performance

`python -m carly_scanner bench` (mock: 30 ms round trip, 50 ms ELM tail wait, 12 PIDs):

| Variant | ms/cycle | Hz | cmd/cycle |
|---|---:|---:|---:|
| Naive: 1 PID per request, no count digit | 964 | 1.0 | 12 |
| Batch ≤6 PIDs, count digit on single-frame only | 161 | 6.2 | 2 |
| Batch + calibrated count digit | 61 | 16.5 | 2 |

PID support is cached per ECU, and ATSH/ATCEA/ATCRA/flow-control state is cached so no
redundant AT commands are sent. Host CPU cost is ~0.7 ms/cycle; the bottleneck is purely
bus/BLE round trips.

## Session logs

Each connection writes one JSON-lines file to `~/.local/share/carly_scanner/sessions/`
(respects `XDG_DATA_HOME`). Record types: `session_start`, `vehicle_info`, `dtc_snapshot`,
`freeze_frame`, `readiness`, `bmw_scan`, `bmw_dtcs`, `clear_dtc`, `note`, `session_end`.
Logs can be browsed in the **5 Logs** tab.

## Troubleshooting

| Symptom | Try |
|---|---|
| `no Carly/ELM BLE adapter found` | Ignition on? Carly app closed? `bluetoothctl power on`, `scan-ble` |
| `BLE scan failed … bluetoothctl` | Bluetooth is powered off / bluetoothd is not running |
| `NO DATA` on everything | Ignition ON; try `--protocol auto` |
| Timeouts in the console | Run `dump` and include the raw console / session log |
| BMW: 0 modules | Car built before 03/2007 (no D-CAN), or the adapter firmware doesn't handle `ATCEA` |

## Architecture

```
carly_scanner/
  core/transport/   base (Transport + '>' framing), carly_ble, generic_elm (serial/TCP), mock_elm
  core/safety.py    command whitelist (the only path out to the adapter)
  core/isotp.py     ELM response parser + ISO-TP reassembly per CAN ID (headers on/off, 11/29-bit, ext. addr.)
  core/session.py   init, protocol detection, serialized command queue, raw log, ATSH/ATCEA cache
  core/obd2.py      modes 01-0A, PID table with formulas/units, readiness, freeze frame, VIN, DTC
  core/uds.py       UDS/KWP2000 read-only client (phase 2)
  core/logstore.py  JSONL session logs
  data/             generic DTC dictionary
  profiles/bmw/     BMW D-CAN addressing, module scan, multi-module DTC, stubs (phase 2)
  scanner.py        controller (used by both the TUI and the headless CLI)
  ui/               Textual TUI
tests/              mock-based tests (pytest)
```

Layering: `profiles/bmw` (job level) → `core/uds.py` / `core/obd2.py` (services) →
`Session` (queue, caching, safety) → `Transport` (bytes).

## Development

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check carly_scanner tests && .venv/bin/ruff format --check carly_scanner tests
.venv/bin/mypy carly_scanner
```

All tests run against the mock adapter and a fake Bleak GATT client — no hardware needed.
See [`CHANGELOG.md`](CHANGELOG.md) for releases and [`docs/NOTES.md`](docs/NOTES.md) for
design notes and the debugging history.

## Project status & roadmap

- ✅ Phase 1: generic OBD-II, TUI, logs, safety guard — done
- ✅ Phase 2: BMW D-CAN module scan + fault memory — done, **unverified on a real car**
- ⏳ First real-car test — see the [checklist](#first-real-test-checklist)
- ⏳ Verify module names/addresses and move them to `VERIFIED`
- 💡 UDS 0x22 DID reading — only for DIDs that can be verified

## Disclaimer

This software talks to your car's control units. It is designed to be read-only, but you use
it at your own risk. Clearing trouble codes resets readiness monitors and may affect your
vehicle's inspection status. Not affiliated with, endorsed by or connected to Carly or BMW.

## License

MIT — see [`LICENSE`](LICENSE).
