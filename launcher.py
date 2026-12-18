"""PyInstaller entry point that preserves the nousflux package context."""
from nousflux.app import main


if __name__ == "__main__":
    raise SystemExit(main())
