"""Allows `python -m fundlens ...` (Python runs this module for `-m <package>`)."""

from fundlens.cli import main

raise SystemExit(main())
