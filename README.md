# NOUSFLUX

**Adaptive RF Movement Analysis**

Understanding through change.

NousFlux is an experimental local desktop application that displays measured changes in RF propagation from compatible serial-connected devices. It runs its service only on `127.0.0.1`; it does not require a cloud account or expose a public web service.

It reports evidence from the attached devices. It does not claim precise location, identity, person count, or movement direction unless those capabilities have been independently validated for the installed hardware and environment.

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
  --collect-all webview --collect-submodules nousflux src/nousflux/app.py
```

The result is written to `dist/`. Code signing and notarization are separate release steps:

- Windows: sign `NousFlux.exe`, then create an installer such as MSIX or Inno Setup.
- macOS: sign the `.app`, notarize it, and distribute a signed DMG.
- Linux: package the executable as an AppImage, `.deb`, Flatpak, or distro-native package.

## Development-name status

“NousFlux” is retained for development. Commercial trademark clearance is incomplete; this project does not represent that as completed research.
