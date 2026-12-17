# PROGRESS — Carly BMW OBD scanner

## TODO (autonom natkørsel)
- [x] 0. Projektopsætning (pyproject, venv, git, LICENSE)
- [x] 1. Transport-lag: base, mock_elm, carly_ble, generic_elm (serial/TCP)
- [x] 2. Sikkerhedsvagt (whitelist af kommandoer mod rigtig hardware)
- [x] 3. ELM-svarparser + ISO-TP reassembly (core/isotp.py)
- [x] 4. Session: init, protokol-detektion, kommando-kø, PID-cache
- [x] 5. OBD2: modes 01-0A, PID-afkodning, readiness, freeze frame, VIN, DTC
- [x] 6. Generisk P-kode-ordbog (kun verificerbare koder)
- [x] 7. Sessionslog (JSONL) + log-browser
- [x] 8. Textual TUI: status, live data, DTC, log, rå-konsol, ryd-DTC m. bekræftelse
- [x] 9. Fase 2: core/uds.py (0x10/0x19/0x22, read-only) + KWP2000-læsning
- [x] 10. Fase 2: profiles/bmw (D-CAN adressering, modul-scan, multi-modul DTC, stubs)
- [~] 11. README, LICENSE (fase 1-version skrevet)
- [ ] 12. Selv-fejlsøgningsrunder (tests, ruff, mypy, review, profilering)

## Log

### 2026-12-17 — Opstart
- **VIGTIGT:** `carly_elm.py` fandtes ikke — hverken i `~/Work/carly` (mappen fandtes ikke)
  eller andre steder på disken. Carly-BLE-transporten (`core/transport/carly_ble.py`) er
  derfor skrevet fra bunden ud fra de oplyste parametre (service 0xFFE0 / char 0xFFE1,
  ELM327 v1.4 ASCII, `\r`-termineret, svar afsluttet af `>`). Den er **ikke** kørt mod
  rigtig adapter (forbudt i natkørslen) → første rigtige test bør være `scan-ble` + `dump --ble`.
- Python 3.13 venv i `.venv` (uv). Deps: textual 8, bleak, pyserial; dev: pytest, ruff, mypy.

### Fase 1 færdig
- Transport-lag: `Transport`-base med fælles `>`-framing; mock, BLE, serial, TCP.
- Sikkerhedsvagt (`core/safety.py`) som whitelist; testet med 60+ parametriserede cases.
- ISO-TP/ELM-parser: headers on/off, med/uden mellemrum, 11/29-bit, interleavede ECU'er,
  CAN extended addressing, sekvensfejl, padding, ELM-fejltekster.
- Session: init (ATZ/E0/L0/S0/H1/AT1/SPx), protokol-detektion via 0100+ATDPN,
  asyncio.Lock-serialiseret kø, ATSH/ATCEA/ATCRA-cache, rå-log med latenstid,
  timeout-recovery der aldrig sender en tom CR.
- OBD2: modes 01/02/03/04/07/09/0A, ~100 PIDs med J1979-formler, readiness (gnist + diesel),
  freeze frame, VIN/CALID/ECU-navn. PID-support caches pr. ECU (0100/0120/0140…);
  batching op til 6 PIDs pr. forespørgsel + ELM-svartælle-ciffer når antallet af svarende
  ECU'er er kendt (sparer adapterens ventetid).
- Generisk DTC-ordbog: 136 koder (kun veletablerede SAE J2012-koder). Alt andet → "ukendt".
- Sessionslog: JSONL pr. session (vehicle_info, dtc_snapshot, readiness, freeze_frame, clear…).
- Textual TUI: statuslinje (MOCK/RIGTIG farvekodet), 5 faner, gauges, DTC-liste m. farvet
  status, readiness, freeze frame, køretøjsinfo, log-browser, altid-synlig rå-konsol.
- Ryd-DTC: bekræftelsesdialog; blokeret mod rigtig hardware uden `--allow-clear-dtc`.
- Tests: 123 grønne (inkl. headless Textual-pilot-tests). ruff + mypy rene.

### Fase 2 færdig (BMW)
- **EdiabasLib/Deep OBD (GPL-3.0, kun læst som reference — ingen kode kopieret):**
  - Lagdeling: EDIABAS-kompatibel job-fortolker (BEST/1, SGBD .prg/.grp) over et
    interface-lag over adapteren. Vores tilsvarende: `profiles/bmw` (job-niveau) →
    `core/uds.py` (services) → `Session` → `Transport`.
  - Deres dokumentation: stock ELM327 (v1.4b/1.5/2.1 anbefalet) understøtter **kun D-CAN
    (BMW fra 03/2007)**; K-line/DS2/KWP kræver erstatningsfirmware. ARM-klonede ELM'er er
    "ofte ikke 100 % kompatible".
  - BLE er ikke nævnt i deres docs (kun Bluetooth SPP, WiFi, USB). Konklusion: Carly-BLE kan
    ikke bare sættes ind som driver uden en BLE→seriel-bro; vores egen transport-abstraktion
    løser det i stedet.
  - **Konsekvens for din bil:** en E87 produceret før 03/2007 har sandsynligvis ikke
    BMW-modulerne på OBD-stikkets CAN — kun emissions-OBD (0x7DF/0x7E8), som virker.
    Hvis BMW-scan giver 0 moduler, er det den mest sandsynlige årsag.
- Hvorfor ikke udsoncan / can-isotp: begge forventer et rå CAN-interface (socketcan o.l.).
  ELM327 laver ISO-TP i firmware og eksponerer kun "send payload / print frames", så deres
  transportlag passer ikke. Vi bruger i stedet egne, tynde implementeringer af de
  standardiserede dele (NRC-navne, DTC-statusbits fra ISO 14229).
- `core/uds.py`: UDS 0x10 (kun 01/03), 0x19 02, 0x22, 0x3E + KWP2000 0x18/0x1A.
  Håndterer NRC 0x78 (response pending).
- `profiles/bmw/dcan.py`: 0x6F1 + ATCEA<addr> + ATCRA 6xx + custom flow control
  (ATFCSH6F1 / ATFCSD<addr>300000 / ATFCSM1). Alt cachet så skift mellem moduler
  kun koster de nødvendige AT-kommandoer. Discovery = TesterPresent 3E 00 (uden FC-opsætning).
  Hurtig-scan (9 kandidater) og fuld scan 0x00–0x7F. DTC-læsning: UDS 0x19 → fallback KWP 0x18.
- **Race condition fundet og rettet:** adressering + forespørgsel var separate
  lås-erhvervelser, så live-polling kunne skifte headers midt i en BMW-forespørgsel.
  Ny `Session.transaction()` (re-entrant pr. task). Test beviser at fejlen opstår uden fixet.
- `profiles/bmw/stubs.py`: CBS-reset, kodning, kode-backup, adaptions-reset →
  `IKKE IMPLEMENTERET — kræver test + backup`.
- UI: BMW-fane med modultabel, fejlhukommelse pr. modul (hex + rå bytes + "UVERIFICERET"),
  stub-liste; live-polling pauses automatisk under BMW-operationer.
- **UVERIFICERET:** alle modul-adresser/-navne (`profiles/bmw/modules.py`), D-CAN-
  adresseringen mod Carly-adapteren (især om ATCEA + custom FC virker på dens firmware),
  KWP-statusbyte-betydning, alle BMW DTC-tekster (vises aldrig — kun hex).
- Tests: 136 grønne. ruff + mypy rene.

## Selv-fejlsøgning

### Runde 1 — frisk kritisk gennemlæsning (session, BLE, parser, UI-workers)
Fundet → rettet:
1. **TUI kunne crashe** på enhver uventet exception i en worker (Textual `exit_on_error=True`).
   → alle workers `exit_on_error=False` + central `on_worker_state_changed` (fejl vises i
   konsol + notifikation); live-poll fanger alt og fortsætter. Test: injicerer fejl, app overlever.
2. **BLE-/TCP-/seriel-disconnect** fik læseren til at vente hele timeouten.
   → `Transport._mark_closed()` vækker ventende læsere; fejler nu straks. Test tilføjet.
3. **ELM-svartælle-ciffer på multi-frame-svar** (uvist om ELM tæller beskeder eller frames —
   tæller den frames, ville 6-PID-batches blive klippet på rigtig hardware).
   → bruges nu kun på single-frame-svar, medmindre en read-only kalibrering ved connect
   beviser at multi-frame er sikker. Mock kan simulere begge adfærder; begge testet.
4. **Ext-adressering**: parser fjernede blindt første byte. → fjernes kun hvis den er 0xF1
   (en PCI-byte kan aldrig starte med 0xF) — virker uanset om ELM'en viser byten.
5. Afkortet single frame blev returneret som gyldig → nu fejl. 29-bit CAN brugte 7DF som
   funktionel header → nu `ATSH DB33F1`. Ikke-CAN sender ikke længere ATSH7DF.
6. ATZ-timeout fik connect til at fejle → fallback til ATWS.
Tests: 143 grønne, ruff + mypy rene.

### Runde 2 — profilering + genforbindelse
Profilering (`python -m carly_scanner bench`, mock: 30 ms rundtur, 50 ms ELM-tail-wait,
12 live-PIDs):

| Variant | ms/cyklus | Hz | kmd/cyklus |
|---|---:|---:|---:|
| Naiv: 1 PID pr. forespørgsel, intet tælle-ciffer (FØR) | 964 | 1.0 | 12 |
| Batch ≤6 PIDs, ciffer kun på single-frame | 161 | 6.2 | 2 |
| Batch + kalibreret tælle-ciffer (EFTER) | 61 | 16.5 | 2 |

→ **~16× hurtigere** live-data. Værts-CPU (parse + afkodning + mock) er 0,7 ms/cyklus —
ubetydelig; flaskehalsen er udelukkende bus/BLE-rundture, så der er ikke mere at hente
host-side. ATSH/ATCEA/ATCRA/ATFC*/ATST-cache betyder 0 ekstra AT-rundture i steady state.

Fundet → rettet:
- **Genforbindelse (ctrl+r) crashede** med `DuplicateIds` (gauges blev monteret før de
  gamle var fjernet). → `await remove_children()` før `mount_all`. Test tilføjet.
- Genforbindelse annullerede kun poll-workeren; en igangværende DTC-/BMW-læsning ramte
  den lukkede transport. → alle adapter-workers annulleres før lukning.
- Testsuiten kørt 3× i træk uden flaky fejl.

### Runde 3 — BLE-transport + sikkerhedsvagt
Fundet → rettet:
- **Sikkerhedsvagt-bypass (vigtigst):** vagten fjernede CR/LF ved normalisering, men
  sessionen sendte den originale streng. `"0100\r2701"` blev bedømt som service 0x01, men
  adapteren ville have udført to kommandoer (inkl. 0x27 security access). Ingen kode
  genererede sådan en streng, men nu afvises alle kontroltegn/`>` eksplicit. Tests tilføjet.
- BLE auto-valg tog stærkeste signal blandt "obd"/"elm"-navne → kunne vælge naboens adapter.
  Nu prioriteres navn med "Carly", så annonceret 0xFFE0, så RSSI. Valgt enhed vises i
  status/konsol (`Transport.describe()`).
- BLE-skrivning kunne bruge op til 180-byte chunks ved stor MTU; mange BLE-UART-broer
  taber data over 20 bytes → altid 20.
- Scan-/notify-fejl gav rå Bleak-exceptions → `TransportError` med hjælpetekst
  ("bluetoothctl power on"); forbindelsen lukkes pænt hvis notify fejler.
- `close()` vækker nu også ventende læsere.
- Nye tests mod en falsk Bleak-klient der bygger bro til mock-ELM'en: scan-rangering,
  ≤20-byte skrivninger, fuld session over "GATT", disconnect midt i en kommando.
Tests: 155 grønne. ruff + mypy rene.
