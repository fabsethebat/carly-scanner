# PROGRESS — Carly BMW OBD scanner

## SUMMARY (read this first)

**Status:** Phases 1 + 2 built, 3 debugging rounds completed, then the BMW hardening pass
(see the log at the end). **194 tests pass**, ruff + mypy clean. Nothing has been run against
a real adapter (as agreed).

**Start:** from the repository checkout (`cd carly-scanner`, see the README's Installation
section): `.venv/bin/python -m carly_scanner` (mock) — see the README for `--ble`. Recommended first test in the car, in this order:
1. `.venv/bin/python -m carly_scanner scan-ble` — does it find the adapter?
2. `.venv/bin/python -m carly_scanner dump --ble` — headless; shows VIN, PIDs, DTCs.
3. `.venv/bin/python -m carly_scanner dump --ble --bmw` — tests the D-CAN addressing.
4. `.venv/bin/python -m carly_scanner --ble` — the TUI.
If something fails: the session log (`~/.local/share/carly_scanner/sessions/`) + the raw console
contain every byte sent/received.

**⚠ `carly_elm.py` did not exist** (nor did the original build folder `~/Work/carly`; the project now lives in the repo checkout). The BLE transport was written
from scratch based on your parameters and has only been tested against a fake Bleak client.

### Stubs (NOT IMPLEMENTED — requires testing + backup) — 4
Service/CBS reset · coding (write) · coding backup · adaptation reset (`profiles/bmw/stubs.py`).

### UNVERIFIED — 7 items
1. The BLE transport against the real Carly adapter (UUIDs, write-without-response, 20-byte chunks).
2. The ELM response-count digit's behavior on multi-frame responses → calibrated automatically on connect
   (see the console: "count digit OK…" / "…only used for single-frame").
3. BMW D-CAN addressing via `ATCEA` + custom flow control on the Carly firmware.
4. All 9 candidate module names/addresses (`profiles/bmw/modules.py`).
5. KWP2000 DTC status byte meaning (shown raw only).
6. BMW fault code texts: not present in the program — hex + raw bytes only.
7. Whether your E87 has D-CAN on the OBD socket at all (only from 03/2007).

### Recommended next steps
1. Run the test sequence above and save the session log.
2. If `dump --bmw` works: compare the module list/trouble codes with the Carly app and move confirmed
   modules to `VERIFIED` in `modules.py`.
3. If `ATCEA` doesn't work: the alternative is raw CAN (`ATCAF0`) with our own ISO-TP — requires
   extending the safety guard with a service check on raw frames (deliberately blocked for now).
4. After that, possibly UDS 0x22 DIDs (reading) — only with DIDs that can be verified.

---
## TODO (autonomous overnight run)
- [x] 0. Project setup (pyproject, venv, git, LICENSE)
- [x] 1. Transport layer: base, mock_elm, carly_ble, generic_elm (serial/TCP)
- [x] 2. Safety guard (whitelist of commands against real hardware)
- [x] 3. ELM response parser + ISO-TP reassembly (core/isotp.py)
- [x] 4. Session: init, protocol detection, command queue, PID cache
- [x] 5. OBD2: modes 01-0A, PID decoding, readiness, freeze frame, VIN, DTC
- [x] 6. Generic P-code dictionary (verifiable codes only)
- [x] 7. Session log (JSONL) + log browser
- [x] 8. Textual TUI: status, live data, DTC, log, raw console, clear DTC with confirmation
- [x] 9. Phase 2: core/uds.py (0x10/0x19/0x22, read-only) + KWP2000 reading
- [x] 10. Phase 2: profiles/bmw (D-CAN addressing, module scan, multi-module DTC, stubs)
- [x] 11. README, LICENSE
- [x] 12. Self-debugging rounds (tests, ruff, mypy, review, profiling)

## Log

### 2026-12-17 — Kickoff
- **IMPORTANT:** `carly_elm.py` did not exist — neither in `~/Work/carly` (the folder did not exist)
  nor anywhere else on disk. The Carly BLE transport (`core/transport/carly_ble.py`) was
  therefore written from scratch based on the given parameters (service 0xFFE0 / char 0xFFE1,
  ELM327 v1.4 ASCII, `\r`-terminated, responses terminated by `>`). It has **not** been run against a
  real adapter (forbidden during the overnight run) → the first real test should be `scan-ble` + `dump --ble`.
- Python 3.13 venv in `.venv` (uv). Deps: textual 8, bleak, pyserial; dev: pytest, ruff, mypy.

### Phase 1 done
- Transport layer: `Transport` base with shared `>` framing; mock, BLE, serial, TCP.
- Safety guard (`core/safety.py`) as a whitelist; tested with 60+ parametrized cases.
- ISO-TP/ELM parser: headers on/off, with/without spaces, 11/29-bit, interleaved ECUs,
  CAN extended addressing, sequence errors, padding, ELM error texts.
- Session: init (ATZ/E0/L0/S0/H1/AT1/SPx), protocol detection via 0100+ATDPN,
  asyncio.Lock-serialized queue, ATSH/ATCEA/ATCRA cache, raw log with latency,
  timeout recovery that never sends an empty CR.
- OBD2: modes 01/02/03/04/07/09/0A, ~100 PIDs with J1979 formulas, readiness (spark + diesel),
  freeze frame, VIN/CALID/ECU name. PID support cached per ECU (0100/0120/0140…);
  batching of up to 6 PIDs per request + ELM response-count digit when the number of responding
  ECUs is known (saves the adapter's wait time).
- Generic DTC dictionary: 136 codes (well-established SAE J2012 codes only). Everything else → "unknown".
- Session log: JSONL per session (vehicle_info, dtc_snapshot, readiness, freeze_frame, clear…).
- Textual TUI: status line (MOCK/REAL color-coded), 5 tabs, gauges, DTC list with colored
  status, readiness, freeze frame, vehicle info, log browser, always-visible raw console.
- Clear DTC: confirmation dialog; blocked against real hardware without `--allow-clear-dtc`.
- Tests: 123 green (incl. headless Textual pilot tests). ruff + mypy clean.

### Phase 2 done (BMW)
- **EdiabasLib/Deep OBD (GPL-3.0, read as reference only — no code copied):**
  - Layering: EDIABAS-compatible job interpreter (BEST/1, SGBD .prg/.grp) over an
    interface layer over the adapter. Our equivalent: `profiles/bmw` (job level) →
    `core/uds.py` (services) → `Session` → `Transport`.
  - Their documentation: stock ELM327 (v1.4b/1.5/2.1 recommended) supports **only D-CAN
    (BMW from 03/2007)**; K-line/DS2/KWP requires replacement firmware. ARM-cloned ELMs are
    "often not 100% compatible".
  - BLE is not mentioned in their docs (only Bluetooth SPP, WiFi, USB). Conclusion: Carly BLE
    can't simply be dropped in as a driver without a BLE→serial bridge; our own transport abstraction
    solves that instead.
  - **Consequence for your car:** an E87 built before 03/2007 most likely does not have
    the BMW modules on the OBD socket's CAN — only emissions OBD (0x7DF/0x7E8), which works.
    If the BMW scan returns 0 modules, that is the most likely cause.
- Why not udsoncan / can-isotp: both expect a raw CAN interface (socketcan etc.).
  The ELM327 does ISO-TP in firmware and only exposes "send payload / print frames", so their
  transport layer doesn't fit. Instead we use our own thin implementations of the
  standardized parts (NRC names, DTC status bits from ISO 14229).
- `core/uds.py`: UDS 0x10 (01/03 only), 0x19 02, 0x22, 0x3E + KWP2000 0x18/0x1A.
  Handles NRC 0x78 (response pending).
- `profiles/bmw/dcan.py`: 0x6F1 + ATCEA<addr> + ATCRA 6xx + custom flow control
  (ATFCSH6F1 / ATFCSD<addr>300000 / ATFCSM1). Everything cached so switching between modules
  only costs the necessary AT commands. Discovery = TesterPresent 3E 00 (without FC setup).
  Quick scan (9 candidates) and full scan 0x00–0x7F. DTC reading: UDS 0x19 → fallback KWP 0x18.
- **Race condition found and fixed:** addressing + request were separate
  lock acquisitions, so live polling could switch headers in the middle of a BMW request.
  New `Session.transaction()` (re-entrant per task). A test proves the bug occurs without the fix.
- `profiles/bmw/stubs.py`: CBS reset, coding, coding backup, adaptation reset →
  `NOT IMPLEMENTED — requires testing + backup`.
- UI: BMW tab with module table, fault memory per module (hex + raw bytes + "UNVERIFIED"),
  stub list; live polling is paused automatically during BMW operations.
- **UNVERIFIED:** all module addresses/names (`profiles/bmw/modules.py`), the D-CAN
  addressing against the Carly adapter (especially whether ATCEA + custom FC work on its firmware),
  KWP status byte meaning, all BMW DTC texts (never shown — hex only).
- Tests: 136 green. ruff + mypy clean.

## Self-debugging

### Round 1 — fresh critical read-through (session, BLE, parser, UI workers)
Found → fixed:
1. **The TUI could crash** on any unexpected exception in a worker (Textual `exit_on_error=True`).
   → all workers `exit_on_error=False` + central `on_worker_state_changed` (errors shown in
   console + notification); live poll catches everything and continues. Test: injects errors, app survives.
2. **BLE/TCP/serial disconnect** made the reader wait out the full timeout.
   → `Transport._mark_closed()` wakes waiting readers; now fails immediately. Test added.
3. **ELM response-count digit on multi-frame responses** (unknown whether the ELM counts messages or frames —
   if it counts frames, 6-PID batches would be truncated on real hardware).
   → now only used on single-frame responses, unless a read-only calibration on connect
   proves multi-frame is safe. The mock can simulate both behaviors; both tested.
4. **Ext. addressing**: the parser blindly stripped the first byte. → only stripped if it is 0xF1
   (a PCI byte can never start with 0xF) — works regardless of whether the ELM shows the byte.
5. A truncated single frame was returned as valid → now an error. 29-bit CAN used 7DF as
   functional header → now `ATSH DB33F1`. Non-CAN no longer sends ATSH7DF.
6. ATZ timeout made connect fail → fallback to ATWS.
Tests: 143 green, ruff + mypy clean.

### Round 2 — profiling + reconnect
Profiling (`python -m carly_scanner bench`, mock: 30 ms round trip, 50 ms ELM tail wait,
12 live PIDs):

| Variant | ms/cycle | Hz | cmd/cycle |
|---|---:|---:|---:|
| Naive: 1 PID per request, no count digit (BEFORE) | 964 | 1.0 | 12 |
| Batch ≤6 PIDs, digit on single-frame only | 161 | 6.2 | 2 |
| Batch + calibrated count digit (AFTER) | 61 | 16.5 | 2 |

→ **~16× faster** live data. Host CPU (parse + decode + mock) is 0.7 ms/cycle —
negligible; the bottleneck is entirely bus/BLE round trips, so there is nothing more to gain
host-side. The ATSH/ATCEA/ATCRA/ATFC*/ATST cache means 0 extra AT round trips in steady state.

Found → fixed:
- **Reconnect (ctrl+r) crashed** with `DuplicateIds` (gauges were mounted before the
  old ones were removed). → `await remove_children()` before `mount_all`. Test added.
- Reconnect only cancelled the poll worker; an in-progress DTC/BMW read hit
  the closed transport. → all adapter workers are cancelled before closing.
- Test suite run 3× in a row with no flaky failures.

### Round 3 — BLE transport + safety guard
Found → fixed:
- **Safety guard bypass (most important):** the guard stripped CR/LF during normalization, but
  the session sent the original string. `"0100\r2701"` was judged as service 0x01, but
  the adapter would have executed two commands (incl. 0x27 security access). No code
  generated such a string, but all control characters/`>` are now explicitly rejected. Tests added.
- BLE auto-select took the strongest signal among "obd"/"elm" names → could pick a neighbor's adapter.
  Now prioritizes a name containing "Carly", then advertised 0xFFE0, then RSSI. The selected device is shown in
  status/console (`Transport.describe()`).
- BLE writes could use up to 180-byte chunks with a large MTU; many BLE-UART bridges
  drop data above 20 bytes → always 20.
- Scan/notify errors produced raw Bleak exceptions → `TransportError` with help text
  ("bluetoothctl power on"); the connection is closed cleanly if notify fails.
- `close()` now also wakes waiting readers.
- New tests against a fake Bleak client bridging to the mock ELM: scan ranking,
  ≤20-byte writes, full session over "GATT", disconnect in the middle of a command.
Tests: 155 green. ruff + mypy clean.

### Wrap-up
- Three rounds: round 1 found 6 problems, round 2 found 2 (reconnect) + profiling,
  round 3 found 1 safety bypass + 4 BLE hardenings. A final pass found only
  CLI validation of `--protocol`. Stopped here to avoid rewriting code that works.
- Final: 155 tests green (run repeatedly, no flakiness), ruff + mypy clean.

### BMW hardening pass (2026-12-20)
- Plain `pytest` works (RealLikeMock is a fixture now).
- Addressing-aware guard in `Session.command()`: no diagnostic payload under a 0x6xx (or
  unknown) header without `ATCEA`; the adapter-state cache follows every AT command and is
  reset by ATZ/ATWS/ATD.
- Per-generation module tables (E 03/2007+, F; G = warning only), `--chassis auto|e|f|g`,
  pre-2007 K-line warning, per-module summary line, F-series mock car.
- README: "Supported BMWs" + first-real-test checklist.
