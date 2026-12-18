# Supported devices and hardware

## Minimum working configuration

| Quantity | Item | Requirement | Purpose |
|---:|---|---|---|
| 2 | ESP32 development boards | Original ESP32 / ESP32-D0WD-V3-class board with USB serial bridge | Reciprocal packet transmitter/receiver nodes |
| 2 | USB data cables | Data-capable, not charge-only | Flashing and serial telemetry |
| 1 | Linux, Windows, or macOS host | Python 3.11+ and two accessible serial ports | Runs NousFlux |
| 1 | 5 V USB power source or powered hub | Adequate for both boards | Stable node power |

The first validated target is the classic ESP32-D0WD-V3 family. Do not assume that CSI layout, antenna routing, or firmware behavior transfers unchanged to ESP32-S2, C3, C6, or other variants. Identify the chip and firmware configuration before collecting comparison data.

## Bundled firmware pair

The current NousFlux package includes the tested reciprocal packet firmware for the registered two-board pair. The wizard reads each board MAC before enabling the flash action and assigns the coordinator/responder image only to its matching board. It never attempts to assign a role to an unregistered MAC.

Flashing is an explicit operator action because it replaces the current firmware. After flash/reset, NousFlux releases the flashing port, reconnects its serial input, and waits for live reciprocal telemetry before it reports a usable sensing chain.

## Antennas and placement

The minimum setup works with the boards’ existing antennas. Keep the two nodes fixed during each recording. Antenna changes, orientation changes, cable movement, and moving metal objects are environmental changes and require a new baseline.

External 2.4 GHz antennas may be useful only when the board exposes the correct RF connector and antenna-selection path. Never attach an antenna to an unknown connector, and never connect two RF outputs together.

## Optional additions

| Item | When useful | What it adds |
|---|---|---|
| Raspberry Pi with Wi-Fi | Existing host already has a usable Wi-Fi connection | Independent Wi-Fi-link context stream |
| USB serial isolator | Long cables, ground-loop concern, or electrically noisy laboratory | Host/node electrical isolation |
| Tripods or nonmetal mounts | Repeatable placement studies | Stable geometry and reproducible trials |
| USB power meter | Suspected brownouts or resets | Evidence for supply stability |
| HackRF or SDR receiver | Separate, authorized RF characterization study | Spectrum context; not required for core NousFlux operation |

## Electrical and RF safety

- Use ordinary USB-powered, low-voltage development boards for the core configuration.
- Do not apply external RF power, mains voltage, or modified supply voltage to a development board as part of normal deployment.
- Keep experimental transmissions on permitted channels and within local rules.
- Treat the installation as an experimental environmental monitor, not a safety, security, medical, or life-critical system.
