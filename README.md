# NOUSFLUX

**Adaptive RF Movement Analysis** · *Understanding through change.*

NousFlux is an experimental, local-first desktop application for observing movement-related change in an indoor radio field. Two compatible ESP32 nodes exchange controlled Wi-Fi packets; the application records accessible link and CSI telemetry, estimates local background variability, and presents the resulting evidence for calibration and review.

![NousFlux measurement architecture](docs/assets/architecture.svg)

![NousFlux first-run wizard detecting the connected serial bridges](docs/assets/setup-wizard.png)

It is deliberately conservative: a changed RF field is not automatically a person, a location, a count, an identity, or a direction. NousFlux displays evidence and decision confidence separately from sensing quality.

## Operator setup wizard

The application opens to its setup wizard by default. It scans attached serial devices, identifies supported USB bridges, and runs a non-destructive ESP32 chip/MAC check. For the registered pair of ESP32-D0WD-V3 boards, it also includes the matched coordinator/responder firmware images. The wizard only enables flashing after both boards have been verified; it matches the board MAC before flashing and requires an explicit confirmation because flashing replaces existing firmware.

After flash/reset, the dashboard automatically reopens the serial links and checks for fresh reciprocal telemetry. It reports missing, stale, or busy inputs as unavailable sensing rather than a no-motion result.

## Documentation

- [Theory and measurement limits](docs/THEORY.md)
- [Supported devices and bill of materials](docs/HARDWARE.md)
- [Operating process and calibration](docs/PROCESS.md)
- [Desktop installation and native packaging](#install)

## What it does

- Runs a local dashboard in a native desktop window on Linux, Windows, and macOS.
- Receives serial telemetry from compatible ESP32 nodes.
- Stores calibration, labels, controls, and local model state per operating-system user.
- Separates packet/link health from a motion-evidence score.
- Supports manual direction/level labels as ground truth for later offline comparison.

## What it does not yet prove

- Whole-building coverage from two nodes.
- Reliable coordinates, range, trajectory, person count, identity, or intent.
- Direction labels without training and held-out physical validation.
- Immunity to people outside the target area, fans, doors, HVAC, other Wi-Fi traffic, or changed antenna placement.

## Install

Install Python 3.11 or later, then:

```sh
python -m pip install .
nousflux
```

The desktop window uses the system webview. On Linux, install a supported WebKit/GTK backend if prompted by pywebview. To run in an ordinary browser instead:

```sh
nousflux --browser
```

## Build a native application

Build on the operating system you intend to distribute for. Cross-compiling is not supported.

```sh
python -m pip install '.[build]'
python -m PyInstaller --noconfirm --clean --windowed --name NousFlux \
  --collect-all webview --collect-submodules nousflux launcher.py
```

The result is written to `dist/`. Code signing and notarization are separate release steps:

- Windows: sign `NousFlux.exe`, then create an installer such as MSIX or Inno Setup.
- macOS: sign the `.app`, notarize it, and distribute a signed DMG.
- Linux: package the executable as an AppImage, `.deb`, Flatpak, or distro-native package.

## Packaged builds

Every push to `main` builds native, unsigned archives for Linux x64, Linux ARM64
(including Raspberry Pi), Windows x64, and macOS ARM64. They are available from
the repository's **Actions** artifacts for 30 days. Pushing a version tag such
as `v0.1.0` also creates a GitHub Release with permanent package downloads and
an accompanying `SHA256SUMS.txt` file.

These archives are not code-signed yet. Verify the published checksum before
running a downloaded package; Windows and macOS will likely present an
unsigned-application warning.

## Development-name status

“NousFlux” is retained for development. Commercial trademark clearance is incomplete; this project does not represent that as completed research.
