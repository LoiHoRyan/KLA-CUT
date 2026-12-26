"""Launcher for KLACUT Desktop Studio & CLI."""
from __future__ import annotations

import sys


def main() -> int:
    args = sys.argv[1:]
    if not args or args == ["--thiet-lap"]:
        from klacut.gui.app import main as gui_main
        return gui_main(args)
    from klacut.cli import main as cli_main
    return cli_main(args)


if __name__ == "__main__":
    sys.exit(main())
