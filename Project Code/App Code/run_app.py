"""Launcher used by PyInstaller (absolute imports keep the frozen build simple)."""
import sys

from solar_app.main import main

if __name__ == "__main__":
    sys.exit(main())
